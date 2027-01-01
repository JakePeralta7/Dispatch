"""Project-scoped authorization: the single source of the 404/403 distinction.

Rules (frozen for every later task, extended by E19 guests):

* role ranking is ``guest < viewer < commenter < member < admin < owner``;
  guests are workspace members whose only data access is the projects they
  were explicitly granted, and their project role is capped at commenter;
* an instance admin is effectively ``owner`` everywhere;
* a workspace owner/admin is effectively ``admin`` on every project in that
  workspace (never ``owner``: project ownership is the membership row);
* everyone else has exactly their ``project_member.role``.

Invisible resources are indistinguishable from missing ones (404); a visible
resource the caller may not modify is a 403. Every lookup filters soft-deleted
workspaces/projects, so a deleted parent reads as gone on every path.
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import Select, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import conflict, forbidden, not_found
from app.models import (
    Project,
    ProjectMember,
    SecurityEvent,
    User,
    Workspace,
    WorkspaceMember,
    utcnow,
)

#: Low to high; index is the rank (owner can do everything an admin can).
#: ``guest`` ranks below viewer: workspace-wide reads and management need
#: viewer+, so a guest reaches only explicitly granted project routes.
#: ``commenter`` is project-only (read plus comment, no task writes).
ROLE_RANK: dict[str, int] = {
    "guest": -1,
    "viewer": 0,
    "commenter": 1,
    "member": 2,
    "admin": 3,
    "owner": 4,
}

#: Roles that receive the workspace-admin project bypass.
_WORKSPACE_ADMIN_ROLES = ("owner", "admin")

#: The workspace role of an external collaborator (E19).
GUEST_ROLE = "guest"

#: Highest project role a guest can ever hold, whatever a stale row says.
GUEST_MAX_PROJECT_ROLE = "commenter"


def role_rank(role: str) -> int:
    """Rank of *role* (unknown roles rank below viewer)."""
    return ROLE_RANK.get(role, -1)


def has_role(role: str | None, minimum: str) -> bool:
    """Whether *role* is at least *minimum*."""
    return role is not None and role_rank(role) >= role_rank(minimum)


def cap_guest_project_role(workspace_role: str | None, project_role: str | None) -> str | None:
    """Cap a guest's project role at commenter (pure, applied everywhere).

    A workspace guest is an external collaborator: even a stale or
    mistakenly granted project row (member/admin/owner) must never become
    write or administration. Non-guests are returned unchanged.
    """
    if workspace_role != GUEST_ROLE or project_role is None:
        return project_role
    if role_rank(project_role) > role_rank(GUEST_MAX_PROJECT_ROLE):
        return GUEST_MAX_PROJECT_ROLE
    return project_role


def project_role_from(
    workspace_role: str | None,
    project_role: str | None,
    *,
    is_instance_admin: bool = False,
) -> str | None:
    """Effective project role from prefetched membership rows.

    The bypass table in one pure function: instance admin → owner; workspace
    owner/admin → admin; otherwise the project membership role capped for
    guests (``None`` when the project is invisible to the caller).
    """
    if is_instance_admin:
        return "owner"
    if workspace_role in _WORKSPACE_ADMIN_ROLES:
        return "admin"
    return cap_guest_project_role(workspace_role, project_role)


def effective_workspace_role(user: User, membership_role: str | None) -> str | None:
    """Workspace role with the instance-admin bypass applied."""
    return "owner" if user.is_instance_admin else membership_role


def can_manage_role(
    actor_role: str | None, current_role: str | None, requested_role: str | None
) -> bool:
    """Membership-management rank gate.

    A caller may grant or modify roles strictly below their own effective rank;
    touching an ``owner`` (current or requested) requires the caller to be an
    owner. Instance admins resolve to ``owner`` before this check, so the
    bypass is inherited rather than re-implemented.
    """
    if actor_role is None:
        return False
    if current_role == "owner" or requested_role == "owner":
        return actor_role == "owner"
    actor_rank = role_rank(actor_role)
    if current_role is not None and role_rank(current_role) >= actor_rank:
        return False
    if requested_role is not None and role_rank(requested_role) >= actor_rank:
        return False
    return True


def authorize_membership_change(
    actor_role: str | None,
    current_role: str | None,
    requested_role: str | None,
    *,
    owner_count: int,
    scope: str,
) -> None:
    """Raise unless *actor_role* may apply this membership change.

    `current_role` is `None` for a new membership, `requested_role` is
    `None` for removal. `scope` names the resource in the last-owner
    message ("project" / "workspace").
    """
    if not can_manage_role(actor_role, current_role, requested_role):
        raise forbidden()
    if current_role == "owner" and requested_role != "owner" and owner_count <= 1:
        raise conflict("last_owner", f"A {scope} must keep at least one owner.")


async def get_workspace(db: AsyncSession, workspace_id: int) -> Workspace | None:
    """The live workspace with *workspace_id*, or ``None`` when gone."""
    workspace = await db.get(Workspace, workspace_id)
    if workspace is None or workspace.deleted_at is not None:
        return None
    return workspace


async def workspace_role_for(db: AsyncSession, user: User, workspace_id: int) -> str | None:
    """The caller's effective workspace role (instance admins are owners)."""
    membership_role = await db.scalar(
        select(WorkspaceMember.role).where(
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.user_id == user.id,
        )
    )
    return effective_workspace_role(user, membership_role)


async def get_accessible_workspace(
    db: AsyncSession, user: User, workspace_id: int
) -> Workspace | None:
    """The workspace when the caller is a member (or instance admin), else ``None``."""
    workspace = await get_workspace(db, workspace_id)
    if workspace is None:
        return None
    if await workspace_role_for(db, user, workspace_id) is None:
        return None
    return workspace


async def _audit_guest_denial(
    db: AsyncSession,
    user: User,
    workspace_id: int,
    *,
    scope: str,
    minimum: str,
    project_id: int | None = None,
    known_role: str | None = None,
) -> None:
    """Record a denied guest probe in the security log (guests only).

    Anonymous-ish noise is avoided by recording only when the caller really is
    a workspace guest. The event is committed immediately because the request
    itself ends in 403 and its session would otherwise roll the row back; the
    check runs before any mutation in every authorization path, so the commit
    cannot publish partial writes. Audit failures never change the denial.
    """
    try:
        role = known_role
        if role is None:
            role = await db.scalar(
                select(WorkspaceMember.role).where(
                    WorkspaceMember.workspace_id == workspace_id,
                    WorkspaceMember.user_id == user.id,
                )
            )
        if role != GUEST_ROLE:
            return
        from app.services import security_audit

        # Coalesce to at most one row per guest per minute: a probing guest
        # cannot grow the audit table without bound, and one row still proves
        # the denial happened. Checked against the table (not process state)
        # so it survives restarts and stays correct with parallel requests.
        recent = await db.scalar(
            select(SecurityEvent.id)
            .where(
                SecurityEvent.event_type == security_audit.GUEST_ACCESS_DENIED,
                SecurityEvent.user_id == user.id,
                SecurityEvent.created_at >= utcnow() - timedelta(minutes=1),
            )
            .limit(1)
        )
        if recent is not None:
            return
        await security_audit.record_security_event(
            db,
            security_audit.GUEST_ACCESS_DENIED,
            "denied",
            user_id=user.id,
            actor_id=user.id,
            detail={
                "scope": scope,
                "workspace_id": workspace_id,
                "project_id": project_id,
                "minimum": minimum,
            },
            commit=True,
        )
    except Exception:  # noqa: BLE001 - auditing must never break the denial
        import logging

        logging.getLogger("dispatch.authz").exception("guest denial audit failed")


async def require_workspace_role(
    db: AsyncSession, user: User, workspace_id: int, minimum: str
) -> tuple[Workspace, str]:
    """Return ``(workspace, role)`` or raise 404 (invisible) / 403 (insufficient)."""
    workspace = await get_workspace(db, workspace_id)
    if workspace is None:
        raise not_found("Workspace")
    role = await workspace_role_for(db, user, workspace_id)
    if role is None:
        # Non-members must not learn that the workspace exists.
        raise not_found("Workspace")
    if not has_role(role, minimum):
        await _audit_guest_denial(
            db,
            user,
            workspace_id,
            scope="workspace",
            minimum=minimum,
            known_role=role,
        )
        raise forbidden()
    return workspace, role


async def get_project(db: AsyncSession, project_id: int) -> Project | None:
    """The live project whose workspace is also live, or ``None``."""
    project = await db.get(Project, project_id)
    if project is None or project.deleted_at is not None:
        return None
    workspace = await db.get(Workspace, project.workspace_id)
    if workspace is None or workspace.deleted_at is not None:
        return None
    return project


async def _project_member_role(db: AsyncSession, user: User, project_id: int) -> str | None:
    return await db.scalar(
        select(ProjectMember.role).where(
            ProjectMember.project_id == project_id,
            ProjectMember.user_id == user.id,
        )
    )


async def effective_project_role(db: AsyncSession, user: User, project: Project) -> str | None:
    """Effective role in *project* per the bypass table, or ``None`` if invisible."""
    if user.is_instance_admin:
        return "owner"
    workspace_role = await workspace_role_for(db, user, project.workspace_id)
    if workspace_role in _WORKSPACE_ADMIN_ROLES:
        return "admin"
    return cap_guest_project_role(workspace_role, await _project_member_role(db, user, project.id))


async def get_accessible_project(
    db: AsyncSession, user: User, project_id: int
) -> tuple[Project, str] | None:
    """``(project, effective_role)`` when visible, else ``None``."""
    project = await get_project(db, project_id)
    if project is None:
        return None
    role = await effective_project_role(db, user, project)
    if role is None:
        return None
    return project, role


async def require_project_role(
    db: AsyncSession, user: User, project_id: int, minimum: str
) -> tuple[Project, str]:
    """Return ``(project, effective_role)`` or raise 404 (invisible) / 403."""
    pair = await get_accessible_project(db, user, project_id)
    if pair is None:
        raise not_found("Project")
    project, role = pair
    if not has_role(role, minimum):
        await _audit_guest_denial(
            db,
            user,
            project.workspace_id,
            scope="project",
            minimum=minimum,
            project_id=project.id,
        )
        raise forbidden()
    return project, role


async def require_project(db: AsyncSession, user: User, project_id: int, minimum: str) -> Project:
    """Authorize and return the project (convenience when the role is unused)."""
    project, _ = await require_project_role(db, user, project_id, minimum)
    return project


async def get_project_resource[T](
    db: AsyncSession,
    model: type[T],
    resource_id: int,
    *,
    project_id: int,
    label: str,
) -> T:
    """Return a project-owned row, or 404 when missing/cross-project."""
    row = await db.get(model, resource_id)
    if row is None or row.project_id != project_id:  # type: ignore[attr-defined]
        raise not_found(label)
    return row


async def visible_project_ids(
    db: AsyncSession, user: User, workspace_id: int
) -> Select[int] | None:
    """Select of live project ids the caller may see in *workspace_id*.

    ``None`` means the workspace itself is invisible (no membership); callers
    substitute ``Project.id.in_(stmt)`` into their list query. Workspace
    owners/admins (and instance admins) see every project; everyone else sees
    the projects they hold a ``project_member`` row for.
    """
    workspace = await get_accessible_workspace(db, user, workspace_id)
    if workspace is None:
        return None
    effective = await workspace_role_for(db, user, workspace_id)
    assert effective is not None  # get_accessible_workspace proved membership
    stmt = select(Project.id).where(
        Project.workspace_id == workspace_id,
        Project.deleted_at.is_(None),
    )
    if has_role(effective, "admin"):
        return stmt
    return stmt.where(
        Project.id.in_(select(ProjectMember.project_id).where(ProjectMember.user_id == user.id))
    )


def visible_project_id_select(user: User) -> Select[int]:
    """Select of every live project id *user* may see, across all workspaces.

    The cross-workspace counterpart of :func:`visible_project_ids`, shared
    by search and the inbox so bypass logic lives in exactly one place:
    instance admins see everything; workspace owners/admins see every
    project in their workspaces; everyone else sees the projects they hold
    a ``project_member`` row for. Deleted projects and projects in deleted
    workspaces are excluded. The caller applies ``Project.id.in_(...)``
    (or the equivalent join) to its own query.
    """
    stmt = (
        select(Project.id)
        .join(Workspace, Workspace.id == Project.workspace_id)
        .where(Project.deleted_at.is_(None), Workspace.deleted_at.is_(None))
    )
    if user.is_instance_admin:
        return stmt
    admin_workspaces = select(WorkspaceMember.workspace_id).where(
        WorkspaceMember.user_id == user.id,
        WorkspaceMember.role.in_(_WORKSPACE_ADMIN_ROLES),
    )
    member_projects = select(ProjectMember.project_id).where(ProjectMember.user_id == user.id)
    return stmt.where(
        or_(
            Project.workspace_id.in_(admin_workspaces),
            Project.id.in_(member_projects),
        )
    )


def admin_project_id_select(user: User) -> Select[int]:
    """Select of every live project where *user* has effective admin+ role.

    Counterpart of :func:`visible_project_id_select` for resources that are
    private to their owner unless a project admin+ may inspect them (time
    entries, timesheets). Instance admins see every project; workspace
    owners/admins are admins of every project in their workspaces; everyone
    else needs a project membership with role owner/admin, capped for guests
    (a guest is never a project admin, whatever a stale row says).
    """
    stmt = (
        select(Project.id)
        .join(Workspace, Workspace.id == Project.workspace_id)
        .where(Project.deleted_at.is_(None), Workspace.deleted_at.is_(None))
    )
    if user.is_instance_admin:
        return stmt
    ws_admin = select(WorkspaceMember.workspace_id).where(
        WorkspaceMember.user_id == user.id,
        WorkspaceMember.role.in_(_WORKSPACE_ADMIN_ROLES),
    )
    # Raw project rows are capped like every other read path: a guest can hold
    # at most commenter, so a stale/legacy owner/admin row in a workspace where
    # the user is a guest must not expose other users' private time data.
    guest_workspaces = select(WorkspaceMember.workspace_id).where(
        WorkspaceMember.user_id == user.id,
        WorkspaceMember.role == GUEST_ROLE,
    )
    pm_admin = (
        select(ProjectMember.project_id)
        .join(Project, Project.id == ProjectMember.project_id)
        .where(
            ProjectMember.user_id == user.id,
            ProjectMember.role.in_(("owner", "admin")),
            Project.workspace_id.not_in(guest_workspaces),
        )
    )
    return stmt.where(or_(Project.workspace_id.in_(ws_admin), Project.id.in_(pm_admin)))


async def may_delete_project(db: AsyncSession, user: User, project: Project) -> bool:
    """Project deletion is project owner or workspace admin+ (not project admin).

    The project role is the *capped* effective role, never the raw membership
    row: a guest can hold at most commenter, so a stale/legacy owner row never
    becomes delete authority (E19 review H1).
    """
    if user.is_instance_admin:
        return True
    workspace_role = await workspace_role_for(db, user, project.workspace_id)
    if has_role(workspace_role, "admin"):
        return True
    project_role = cap_guest_project_role(
        workspace_role, await _project_member_role(db, user, project.id)
    )
    return project_role == "owner"
